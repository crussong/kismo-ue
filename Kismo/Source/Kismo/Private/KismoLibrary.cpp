#include "KismoLibrary.h"

#include "Blueprint/WidgetTree.h"
#include "Components/CanvasPanel.h"
#include "Components/PanelWidget.h"
#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraphUtilities.h"
#include "Engine/Blueprint.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/CompilerResultsLog.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "Logging/TokenizedMessage.h"
#include "UObject/Package.h"
#include "WidgetBlueprint.h"
#include "WidgetBlueprintEditorUtils.h"
#include "EdGraphSchema_K2.h"
#include "K2Node_CallFunction.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_FunctionResult.h"

static UEdGraph* KismoFindGraph(UBlueprint* Blueprint, FName GraphName)
{
	TArray<UEdGraph*> Graphs;
	Blueprint->GetAllGraphs(Graphs);
	for (UEdGraph* Graph : Graphs)
	{
		if (Graph && Graph->GetFName() == GraphName)
		{
			return Graph;
		}
	}
	return nullptr;
}

TArray<FString> UKismoLibrary::ListGraphs(UBlueprint* Blueprint)
{
	TArray<FString> Names;
	if (!Blueprint)
	{
		return Names;
	}
	TArray<UEdGraph*> Graphs;
	Blueprint->GetAllGraphs(Graphs);
	for (UEdGraph* Graph : Graphs)
	{
		if (Graph)
		{
			Names.Add(Graph->GetName());
		}
	}
	return Names;
}

int32 UKismoLibrary::ReplaceGraphNodes(UBlueprint* Blueprint, FName GraphName, const FString& Text, int32& OutRemoved, TArray<FString>& OutImported)
{
	OutRemoved = 0;
	OutImported.Reset();
	if (!Blueprint)
	{
		return -1;
	}
	UEdGraph* Graph = KismoFindGraph(Blueprint, GraphName);
	if (!Graph)
	{
		return -1;
	}
	Blueprint->Modify();
	Graph->Modify();

	// Ctrl+A, Del. A function graph (also the construction script) keeps its entry node: the function is defined by it,
	// and the editor never deletes it either.
	UK2Node_FunctionEntry* KeptEntry = nullptr;
	TArray<UEdGraphNode*> Old = Graph->Nodes;
	for (UEdGraphNode* Node : Old)
	{
		if (!Node)
		{
			continue;
		}
		if (UK2Node_FunctionEntry* Entry = Cast<UK2Node_FunctionEntry>(Node))
		{
			if (!KeptEntry)
			{
				KeptEntry = Entry;
				KeptEntry->Modify();
				KeptEntry->BreakAllNodeLinks();
				continue;
			}
		}
		FBlueprintEditorUtils::RemoveNode(Blueprint, Node, /*bDontRecompile=*/true);
		++OutRemoved;
	}

	// Ctrl+V (like FBlueprintEditor::PasteNodesHere: import, then fresh GUIDs). The editor refuses a pasted entry node
	// while the graph has one (UK2Node_FunctionEntry::IsCompatibleWithGraph), and every link to it would be dropped.
	// So the kept entry leaves the node list during the import and the pasted one is merged into it below.
	if (KeptEntry)
	{
		Graph->Nodes.Remove(KeptEntry);
	}
	TSet<UEdGraphNode*> Pasted;
	FEdGraphUtilities::ImportNodesFromText(Graph, Text, Pasted);
	if (KeptEntry)
	{
		Graph->Nodes.Add(KeptEntry);
	}
	TArray<UK2Node_FunctionEntry*> PastedEntries;
	for (UEdGraphNode* Node : Pasted)
	{
		if (Node)
		{
			Node->CreateNewGuid();
			OutImported.Add(Node->GetName());
			if (UK2Node_FunctionEntry* Entry = Cast<UK2Node_FunctionEntry>(Node))
			{
				PastedEntries.Add(Entry);
			}
		}
	}

	// A pasted entry node merges into the kept one: its links, position and local variables move over, then it goes.
	if (KeptEntry)
	{
		for (UK2Node_FunctionEntry* Entry : PastedEntries)
		{
			for (UEdGraphPin* Pin : Entry->Pins)
			{
				UEdGraphPin* Target = Pin ? KeptEntry->FindPin(Pin->PinName, Pin->Direction) : nullptr;
				if (!Target)
				{
					continue;
				}
				TArray<UEdGraphPin*> Links = Pin->LinkedTo;
				for (UEdGraphPin* Other : Links)
				{
					Pin->BreakLinkTo(Other);
					Target->MakeLinkTo(Other);
				}
			}
			KeptEntry->NodePosX = Entry->NodePosX;
			KeptEntry->NodePosY = Entry->NodePosY;
			if (Entry->LocalVariables.Num() > 0)
			{
				KeptEntry->LocalVariables = Entry->LocalVariables;
			}
			FBlueprintEditorUtils::RemoveNode(Blueprint, Entry, /*bDontRecompile=*/true);
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Pasted.Num();
}

int32 UKismoLibrary::ExportGraphNodes(UBlueprint* Blueprint, FName GraphName, FString& OutText)
{
	OutText.Reset();
	if (!Blueprint)
	{
		return -1;
	}
	UEdGraph* Graph = KismoFindGraph(Blueprint, GraphName);
	if (!Graph)
	{
		return -1;
	}
	// Ctrl+A, Ctrl+C (like FBlueprintEditor::CopySelectedNodes)
	TSet<UObject*> Nodes;
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (Node && Node->CanDuplicateNode())
		{
			Node->PrepareForCopying();
			Nodes.Add(Node);
		}
	}
	FEdGraphUtilities::ExportNodesToText(Nodes, OutText);
	return Nodes.Num();
}

int32 UKismoLibrary::ExportWidgetTree(UWidgetBlueprint* Blueprint, FString& OutText)
{
	OutText.Reset();
	if (!Blueprint || !Blueprint->WidgetTree)
	{
		return -1;
	}
	UWidget* Root = Blueprint->WidgetTree->RootWidget;
	if (!Root)
	{
		return 0;
	}
	// Root selected, Ctrl+C (like FWidgetBlueprintEditorUtils::CopyWidgetsInternal)
	TArray<UWidget*> Widgets;
	Widgets.Add(Root);
	UWidgetTree::GetChildWidgets(Root, Widgets);
	FWidgetBlueprintEditorUtils::ExportWidgetsToText(Widgets, OutText);
	return Widgets.Num();
}

int32 UKismoLibrary::ReplaceWidgetTree(UWidgetBlueprint* Blueprint, const FString& Text)
{
	if (!Blueprint || !Blueprint->WidgetTree)
	{
		return -1;
	}
	UWidgetTree* Tree = Blueprint->WidgetTree;
	Blueprint->Modify();
	Tree->Modify();

	// Ctrl+A, Del: detach every widget and rename it out of the way, so its name is free for the import
	TArray<UWidget*> Old;
	Tree->GetAllWidgets(Old);
	for (UWidget* Widget : Old)
	{
		if (!Widget)
		{
			continue;
		}
		Widget->RemoveFromParent();
		const FName Gone = MakeUniqueObjectName(GetTransientPackage(), Widget->GetClass(), FName(*(Widget->GetName() + TEXT("_KismoOld"))));
		Widget->Rename(*Gone.ToString(), GetTransientPackage(), REN_DontCreateRedirectors | REN_NonTransactional | REN_DoNotDirty);
		Widget->MarkAsGarbage();
	}
	Tree->RootWidget = nullptr;

	// Ctrl+V
	TSet<UWidget*> Pasted;
	TMap<FName, UWidgetSlotPair*> SlotData;
	FWidgetBlueprintEditorUtils::ImportWidgetsFromText(Blueprint, Text, Pasted, SlotData);
	TArray<UWidget*> Roots;
	for (UWidget* Widget : Pasted)
	{
		if (Widget && Widget->GetParent() == nullptr)
		{
			Roots.Add(Widget);
		}
	}
	if (Roots.Num() == 1)
	{
		Tree->RootWidget = Roots[0];
	}
	else if (Roots.Num() > 1)
	{
		UCanvasPanel* Canvas = Tree->ConstructWidget<UCanvasPanel>(UCanvasPanel::StaticClass());
		Tree->RootWidget = Canvas;
		for (UWidget* Root : Roots)
		{
			Canvas->AddChild(Root);
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Pasted.Num();
}

TArray<FString> UKismoLibrary::CompileWithLog(UBlueprint* Blueprint)
{
	TArray<FString> Lines;
	if (!Blueprint)
	{
		Lines.Add(TEXT("Error: no Blueprint"));
		return Lines;
	}
	FCompilerResultsLog Results;
	Results.bSilentMode = true;
	FKismetEditorUtilities::CompileBlueprint(Blueprint, EBlueprintCompileOptions::SkipGarbageCollection, &Results);
	for (const TSharedRef<FTokenizedMessage>& Message : Results.Messages)
	{
		const TCHAR* Kind = TEXT("Note");
		switch (Message->GetSeverity())
		{
		case EMessageSeverity::Error: Kind = TEXT("Error"); break;
		case EMessageSeverity::PerformanceWarning:
		case EMessageSeverity::Warning: Kind = TEXT("Warning"); break;
		default: break;
		}
		Lines.Add(FString::Printf(TEXT("%s: %s"), Kind, *Message->ToText().ToString()));
	}
	Lines.Add(FString::Printf(TEXT("Status: %d errors, %d warnings"), Results.NumErrors, Results.NumWarnings));
	return Lines;
}

FString UKismoLibrary::AddOverrideForwarder(UBlueprint* Blueprint, FName OverrideName, FName EventName)
{
	if (!Blueprint || !Blueprint->ParentClass)
	{
		return TEXT("Error: no Blueprint");
	}
	UFunction* Parent = Blueprint->ParentClass->FindFunctionByName(OverrideName);
	if (!Parent)
	{
		return TEXT("Error: parent function not found");
	}
	if (UEdGraph* Old = KismoFindGraph(Blueprint, OverrideName))
	{
		FBlueprintEditorUtils::RemoveGraph(Blueprint, Old, EGraphRemoveFlags::Recompile);
	}
	UEdGraph* Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, OverrideName, UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
	FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, Graph, /*bIsUserCreated=*/false, Parent->GetOwnerClass());

	UK2Node_FunctionEntry* Entry = nullptr;
	UK2Node_FunctionResult* Result = nullptr;
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (!Entry) { Entry = Cast<UK2Node_FunctionEntry>(Node); }
		if (!Result) { Result = Cast<UK2Node_FunctionResult>(Node); }
	}
	if (!Entry)
	{
		return TEXT("Error: no entry node");
	}
	if (!Result)
	{
		FGraphNodeCreator<UK2Node_FunctionResult> Creator(*Graph);
		Result = Creator.CreateNode();
		Result->FunctionReference = Entry->FunctionReference;
		Result->NodePosX = 700;
		Creator.Finalize();
	}

	UFunction* Target = Blueprint->SkeletonGeneratedClass ? Blueprint->SkeletonGeneratedClass->FindFunctionByName(EventName) : nullptr;
	if (!Target && Blueprint->GeneratedClass)
	{
		Target = Blueprint->GeneratedClass->FindFunctionByName(EventName);
	}
	if (!Target)
	{
		return TEXT("Error: event not found (compile the event graph first)");
	}
	FGraphNodeCreator<UK2Node_CallFunction> CallCreator(*Graph);
	UK2Node_CallFunction* Call = CallCreator.CreateNode();
	Call->FunctionReference.SetSelfMember(EventName);
	Call->NodePosX = 350;
	CallCreator.Finalize();

	const UEdGraphSchema_K2* K2 = GetDefault<UEdGraphSchema_K2>();
	UEdGraphPin* EntryThen = K2->FindExecutionPin(*Entry, EGPD_Output);
	UEdGraphPin* CallExec = Call->GetExecPin();
	UEdGraphPin* CallThen = Call->GetThenPin();
	UEdGraphPin* ResultExec = K2->FindExecutionPin(*Result, EGPD_Input);
	int32 Linked = 0;
	if (EntryThen && CallExec) { K2->TryCreateConnection(EntryThen, CallExec); }
	if (CallThen && ResultExec) { K2->TryCreateConnection(CallThen, ResultExec); }
	for (UEdGraphPin* Pin : Entry->Pins)
	{
		if (Pin->Direction != EGPD_Output || Pin->PinType.PinCategory == UEdGraphSchema_K2::PC_Exec)
		{
			continue;
		}
		if (UEdGraphPin* In = Call->FindPin(Pin->PinName, EGPD_Input))
		{
			if (K2->TryCreateConnection(Pin, In)) { ++Linked; }
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return FString::Printf(TEXT("ok: %s -> %s, %d parameters"), *OverrideName.ToString(), *EventName.ToString(), Linked);
}


bool UKismoLibrary::AddMemberVariable(UBlueprint* Blueprint, FName Name, FName PinCategory, FName PinSubCategory)
{
	if (!Blueprint || Name.IsNone() || PinCategory.IsNone())
	{
		return false;
	}
	if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
	{
		return false;
	}
	FEdGraphPinType Type;
	Type.PinCategory = PinCategory;
	Type.PinSubCategory = PinSubCategory;
	const bool bOk = FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, Type);
	if (bOk)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bOk;
}


bool UKismoLibrary::AddArrayMemberVariable(UBlueprint* Blueprint, FName Name, FName PinCategory, FName PinSubCategory)
{
	if (!Blueprint || Name.IsNone() || PinCategory.IsNone())
	{
		return false;
	}
	if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
	{
		return false;
	}
	FEdGraphPinType Type;
	Type.PinCategory = PinCategory;
	Type.PinSubCategory = PinSubCategory;
	Type.ContainerType = EPinContainerType::Array;
	const bool bOk = FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, Type);
	if (bOk)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bOk;
}


bool UKismoLibrary::AddObjectMemberVariable(UBlueprint* Blueprint, FName Name, const FString& ClassPath)
{
	if (!Blueprint || Name.IsNone())
	{
		return false;
	}
	if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
	{
		return false;
	}
	UClass* Class = LoadObject<UClass>(nullptr, *ClassPath);
	if (!Class)
	{
		return false;
	}
	FEdGraphPinType Type;
	Type.PinCategory = UEdGraphSchema_K2::PC_Object;
	Type.PinSubCategoryObject = Class;
	const bool bOk = FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, Type);
	if (bOk)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bOk;
}


bool UKismoLibrary::AddStructMemberVariable(UBlueprint* Blueprint, FName Name, const FString& StructPath, bool bArray)
{
	if (!Blueprint || Name.IsNone())
	{
		return false;
	}
	if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
	{
		return false;
	}
	UScriptStruct* Struct = LoadObject<UScriptStruct>(nullptr, *StructPath);
	if (!Struct)
	{
		return false;
	}
	FEdGraphPinType Type;
	Type.PinCategory = UEdGraphSchema_K2::PC_Struct;
	Type.PinSubCategoryObject = Struct;
	Type.ContainerType = bArray ? EPinContainerType::Array : EPinContainerType::None;
	const bool bOk = FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, Type);
	if (bOk)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bOk;
}
