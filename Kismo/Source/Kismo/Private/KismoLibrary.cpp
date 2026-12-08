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
#include "Blueprint/UserWidget.h"
#include "Editor.h"
#include "Engine/TextureRenderTarget2D.h"
#include "GraphEditor.h"
#include "SGraphPanel.h"
#include "Styling/CoreStyle.h"
#include "Widgets/Layout/SBorder.h"
#include "ImageCore.h"
#include "ImageUtils.h"
#include "Misc/Paths.h"
#include "RenderingThread.h"
#include "Slate/WidgetRenderer.h"
#include "Framework/Application/SlateApplication.h"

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


// ---------------------------------------------------------------------------------------------------------------
// Patching a graph: add nodes, wire and unwire pins, delete nodes, type values into pins
// ---------------------------------------------------------------------------------------------------------------
static UEdGraphNode* KismoFindNode(UEdGraph* Graph, FName Name)
{
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (Node && Node->GetFName() == Name)
		{
			return Node;
		}
	}
	return nullptr;
}

static FString KismoPinNames(UEdGraphNode* Node)
{
	TArray<FString> Names;
	for (UEdGraphPin* Pin : Node->Pins)
	{
		if (Pin && !Pin->bHidden)
		{
			Names.Add(Pin->PinName.ToString());
		}
	}
	return FString::Join(Names, TEXT(", "));
}

/** Finds Graph, Node and Pin, or fills OutError. */
static UEdGraphPin* KismoFindPin(UBlueprint* Blueprint, FName GraphName, FName NodeName, FName PinName, UEdGraph*& OutGraph, FString& OutError)
{
	OutGraph = Blueprint ? KismoFindGraph(Blueprint, GraphName) : nullptr;
	if (!OutGraph)
	{
		OutError = FString::Printf(TEXT("Error: no graph %s"), *GraphName.ToString());
		return nullptr;
	}
	UEdGraphNode* Node = KismoFindNode(OutGraph, NodeName);
	if (!Node)
	{
		OutError = FString::Printf(TEXT("Error: no node %s in %s"), *NodeName.ToString(), *GraphName.ToString());
		return nullptr;
	}
	UEdGraphPin* Pin = Node->FindPin(PinName);
	if (!Pin)
	{
		// Also accept the name the editor shows (e.g. "Target" for "self", "In String" for "InString")
		for (UEdGraphPin* Candidate : Node->Pins)
		{
			if (Candidate && Candidate->GetDisplayName().ToString().Replace(TEXT(" "), TEXT("")).Equals(PinName.ToString().Replace(TEXT(" "), TEXT("")), ESearchCase::IgnoreCase))
			{
				Pin = Candidate;
				break;
			}
		}
	}
	if (!Pin)
	{
		OutError = FString::Printf(TEXT("Error: node %s has no pin %s (pins: %s)"), *NodeName.ToString(), *PinName.ToString(), *KismoPinNames(Node));
	}
	return Pin;
}

int32 UKismoLibrary::AddGraphNodes(UBlueprint* Blueprint, FName GraphName, const FString& Text, TArray<FString>& OutImported)
{
	OutImported.Reset();
	UEdGraph* Graph = Blueprint ? KismoFindGraph(Blueprint, GraphName) : nullptr;
	if (!Graph)
	{
		return -1;
	}
	Blueprint->Modify();
	Graph->Modify();
	TSet<UEdGraphNode*> Pasted;
	FEdGraphUtilities::ImportNodesFromText(Graph, Text, Pasted);
	for (UEdGraphNode* Node : Pasted)
	{
		if (Node)
		{
			Node->CreateNewGuid();
			OutImported.Add(Node->GetName());
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Pasted.Num();
}

TArray<FString> UKismoLibrary::ListGraphNodes(UBlueprint* Blueprint, FName GraphName)
{
	TArray<FString> Names;
	if (UEdGraph* Graph = Blueprint ? KismoFindGraph(Blueprint, GraphName) : nullptr)
	{
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (Node)
			{
				Names.Add(Node->GetName());
			}
		}
	}
	return Names;
}

FString UKismoLibrary::LinkPins(UBlueprint* Blueprint, FName GraphName, FName NodeA, FName PinA, FName NodeB, FName PinB)
{
	UEdGraph* Graph = nullptr;
	FString Error;
	UEdGraphPin* A = KismoFindPin(Blueprint, GraphName, NodeA, PinA, Graph, Error);
	if (!A)
	{
		return Error;
	}
	UEdGraphPin* B = KismoFindPin(Blueprint, GraphName, NodeB, PinB, Graph, Error);
	if (!B)
	{
		return Error;
	}
	const UEdGraphSchema* Schema = Graph->GetSchema();
	const FPinConnectionResponse Response = Schema->CanCreateConnection(A, B);
	if (Response.Response == CONNECT_RESPONSE_DISALLOW)
	{
		return FString::Printf(TEXT("Error: %s.%s -> %s.%s refused: %s"), *NodeA.ToString(), *PinA.ToString(), *NodeB.ToString(), *PinB.ToString(), *Response.Message.ToString());
	}
	Blueprint->Modify();
	Graph->Modify();
	if (!Schema->TryCreateConnection(A, B))
	{
		return FString::Printf(TEXT("Error: %s.%s -> %s.%s not connected"), *NodeA.ToString(), *PinA.ToString(), *NodeB.ToString(), *PinB.ToString());
	}
	FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);
	const FString Note = Response.Message.IsEmpty() ? FString() : FString::Printf(TEXT(" (%s)"), *Response.Message.ToString());
	return FString::Printf(TEXT("ok: %s.%s -> %s.%s%s"), *NodeA.ToString(), *PinA.ToString(), *NodeB.ToString(), *PinB.ToString(), *Note);
}

FString UKismoLibrary::UnlinkPins(UBlueprint* Blueprint, FName GraphName, FName NodeA, FName PinA, FName NodeB, FName PinB)
{
	UEdGraph* Graph = nullptr;
	FString Error;
	UEdGraphPin* A = KismoFindPin(Blueprint, GraphName, NodeA, PinA, Graph, Error);
	if (!A)
	{
		return Error;
	}
	UEdGraphPin* B = nullptr;
	if (!NodeB.IsNone())
	{
		B = KismoFindPin(Blueprint, GraphName, NodeB, PinB, Graph, Error);
		if (!B)
		{
			return Error;
		}
	}
	Blueprint->Modify();
	Graph->Modify();
	const UEdGraphSchema* Schema = Graph->GetSchema();
	int32 Broken = 0;
	if (B)
	{
		if (A->LinkedTo.Contains(B))
		{
			Schema->BreakSinglePinLink(A, B);
			Broken = 1;
		}
	}
	else
	{
		Broken = A->LinkedTo.Num();
		Schema->BreakPinLinks(*A, true);
	}
	FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);
	return FString::Printf(TEXT("ok: %d links broken"), Broken);
}

FString UKismoLibrary::RemoveGraphNode(UBlueprint* Blueprint, FName GraphName, FName NodeName)
{
	UEdGraph* Graph = Blueprint ? KismoFindGraph(Blueprint, GraphName) : nullptr;
	if (!Graph)
	{
		return FString::Printf(TEXT("Error: no graph %s"), *GraphName.ToString());
	}
	UEdGraphNode* Node = KismoFindNode(Graph, NodeName);
	if (!Node)
	{
		return FString::Printf(TEXT("Error: no node %s in %s"), *NodeName.ToString(), *GraphName.ToString());
	}
	if (!Node->CanUserDeleteNode())
	{
		return FString::Printf(TEXT("Error: %s can't be deleted (the editor doesn't allow it either)"), *NodeName.ToString());
	}
	Blueprint->Modify();
	Graph->Modify();
	FBlueprintEditorUtils::RemoveNode(Blueprint, Node, /*bDontRecompile=*/true);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return FString::Printf(TEXT("ok: %s removed"), *NodeName.ToString());
}

FString UKismoLibrary::SetPinDefault(UBlueprint* Blueprint, FName GraphName, FName NodeName, FName PinName, const FString& Value)
{
	UEdGraph* Graph = nullptr;
	FString Error;
	UEdGraphPin* Pin = KismoFindPin(Blueprint, GraphName, NodeName, PinName, Graph, Error);
	if (!Pin)
	{
		return Error;
	}
	if (Pin->Direction != EGPD_Input)
	{
		return FString::Printf(TEXT("Error: %s.%s is an output pin"), *NodeName.ToString(), *PinName.ToString());
	}
	if (Pin->LinkedTo.Num() > 0)
	{
		return FString::Printf(TEXT("Error: %s.%s is wired, so a typed value has no effect (unlink it first)"), *NodeName.ToString(), *PinName.ToString());
	}
	const UEdGraphSchema* Schema = Graph->GetSchema();
	const FName Category = Pin->PinType.PinCategory;
	FString Checked = Value;
	// The graph's own check lets anything through for bools and numbers; the editor's input boxes don't
	if (Pin->PinType.ContainerType == EPinContainerType::None)
	{
		if (Category == UEdGraphSchema_K2::PC_Boolean)
		{
			if (Value.Equals(TEXT("true"), ESearchCase::IgnoreCase) || Value == TEXT("1")) { Checked = TEXT("true"); }
			else if (Value.Equals(TEXT("false"), ESearchCase::IgnoreCase) || Value == TEXT("0")) { Checked = TEXT("false"); }
			else { return FString::Printf(TEXT("Error: %s.%s takes true or false, not %s"), *NodeName.ToString(), *PinName.ToString(), *Value); }
		}
		else if ((Category == UEdGraphSchema_K2::PC_Int || Category == UEdGraphSchema_K2::PC_Int64 || Category == UEdGraphSchema_K2::PC_Real
			|| (Category == UEdGraphSchema_K2::PC_Byte && !Pin->PinType.PinSubCategoryObject.IsValid())) && !Value.IsNumeric())
		{
			return FString::Printf(TEXT("Error: %s.%s takes a number, not %s"), *NodeName.ToString(), *PinName.ToString(), *Value);
		}
		else if (UEnum* Enum = Cast<UEnum>(Pin->PinType.PinSubCategoryObject.Get()))
		{
			if (Enum->GetIndexByNameString(Value) == INDEX_NONE)
			{
				TArray<FString> Entries;
				for (int32 i = 0; i < Enum->NumEnums() - 1; ++i)
				{
					Entries.Add(Enum->GetNameStringByIndex(i));
				}
				return FString::Printf(TEXT("Error: %s.%s takes one of %s"), *NodeName.ToString(), *PinName.ToString(), *FString::Join(Entries, TEXT(", ")));
			}
		}
	}
	UObject* Object = nullptr;
	FText Text;
	FString Plain;
	if (Category == UEdGraphSchema_K2::PC_Object || Category == UEdGraphSchema_K2::PC_Class
		|| Category == UEdGraphSchema_K2::PC_SoftObject || Category == UEdGraphSchema_K2::PC_SoftClass
		|| Category == UEdGraphSchema_K2::PC_Interface)
	{
		if (!Value.IsEmpty() && !Value.Equals(TEXT("None")))
		{
			Object = LoadObject<UObject>(nullptr, *Value);
			if (!Object)
			{
				return FString::Printf(TEXT("Error: %s not found"), *Value);
			}
		}
	}
	else if (Category == UEdGraphSchema_K2::PC_Text)
	{
		Text = FText::FromString(Value);
	}
	else
	{
		Plain = Checked;
	}
	const FString Invalid = Schema->IsPinDefaultValid(Pin, Plain, Object, Text);
	if (!Invalid.IsEmpty())
	{
		return FString::Printf(TEXT("Error: %s.%s = %s refused: %s"), *NodeName.ToString(), *PinName.ToString(), *Value, *Invalid);
	}
	Blueprint->Modify();
	Graph->Modify();
	if (Object || Category == UEdGraphSchema_K2::PC_Object || Category == UEdGraphSchema_K2::PC_Class
		|| Category == UEdGraphSchema_K2::PC_SoftObject || Category == UEdGraphSchema_K2::PC_SoftClass
		|| Category == UEdGraphSchema_K2::PC_Interface)
	{
		Schema->TrySetDefaultObject(*Pin, Object);
	}
	else if (Category == UEdGraphSchema_K2::PC_Text)
	{
		Schema->TrySetDefaultText(*Pin, Text);
	}
	else
	{
		Schema->TrySetDefaultValue(*Pin, Plain);
	}
	FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);
	return FString::Printf(TEXT("ok: %s.%s = %s"), *NodeName.ToString(), *PinName.ToString(), *Value);
}

// ---------------------------------------------------------------------------------------------------------------
// Pictures: a widget as it looks at runtime, a graph as the graph editor shows it
// ---------------------------------------------------------------------------------------------------------------
static FString KismoSaveTarget(UTextureRenderTarget2D* Target, const FString& PngPath)
{
	FlushRenderingCommands();
	FImage Image;
	if (!FImageUtils::GetRenderTargetImage(Target, Image))
	{
		return TEXT("Error: could not read the render target");
	}
	// The target holds linear colors (the renderer runs without gamma); encode them to sRGB exactly once
	Image.GammaSpace = EGammaSpace::Linear;
	FImage Encoded;
	Image.CopyTo(Encoded, ERawImageFormat::BGRA8, EGammaSpace::sRGB);
	IFileManager::Get().MakeDirectory(*FPaths::GetPath(PngPath), true);
	if (!FImageUtils::SaveImageByExtension(*PngPath, Encoded))
	{
		return FString::Printf(TEXT("Error: could not write %s"), *PngPath);
	}
	return FString::Printf(TEXT("ok: %s %dx%d"), *PngPath, Encoded.SizeX, Encoded.SizeY);
}

static bool KismoCanRender(FString& OutError)
{
	if (!GEditor || IsRunningCommandlet() || !FSlateApplication::IsInitialized() || !FApp::CanEverRender())
	{
		OutError = TEXT("Error: rendering needs the full editor (not a commandlet or -nullrhi)");
		return false;
	}
	return true;
}

FString UKismoLibrary::RenderWidget(UWidgetBlueprint* Blueprint, const FString& PngPath, int32 Width, int32 Height, FLinearColor Background)
{
	FString Error;
	if (!KismoCanRender(Error))
	{
		return Error;
	}
	if (!Blueprint || !Blueprint->GeneratedClass || !Blueprint->GeneratedClass->IsChildOf(UUserWidget::StaticClass()))
	{
		return TEXT("Error: not a compiled widget Blueprint");
	}
	UWorld* World = GEditor->GetEditorWorldContext().World();
	UUserWidget* Widget = CreateWidget<UUserWidget>(World, Blueprint->GeneratedClass.Get());
	if (!Widget)
	{
		return TEXT("Error: could not create the widget");
	}
	const FVector2D Size(FMath::Max(Width, 16), FMath::Max(Height, 16));
	TSharedRef<SWidget> Slate = Widget->TakeWidget();
	if (Background.A > 0.f)
	{
		// The renderer always clears to transparent, so the background is a border behind the widget
		Slate = SNew(SBorder)
			.BorderImage(FCoreStyle::Get().GetBrush("WhiteBrush"))
			.BorderBackgroundColor(Background)
			.Padding(0.f)
			[
				Slate
			];
	}
	FWidgetRenderer Renderer(/*bUseGammaCorrection=*/false, /*bInClearTarget=*/true);  // linear: the PNG writer encodes sRGB once
	UTextureRenderTarget2D* Target = FWidgetRenderer::CreateTargetFor(Size, TF_Bilinear, false);
	// A few frames: the first one only lays the widgets out, later ones settle text and images
	for (int32 Frame = 0; Frame < 4; ++Frame)
	{
		Renderer.DrawWidget(Target, Slate, Size, 0.f);
	}
	const FString Result = KismoSaveTarget(Target, PngPath);
	Widget->RemoveFromParent();
	Widget->MarkAsGarbage();
	return Result;
}

FString UKismoLibrary::RenderGraph(UBlueprint* Blueprint, FName GraphName, const FString& PngPath, int32 MaxSize)
{
	FString Error;
	if (!KismoCanRender(Error))
	{
		return Error;
	}
	UEdGraph* Graph = Blueprint ? KismoFindGraph(Blueprint, GraphName) : nullptr;
	if (!Graph)
	{
		return FString::Printf(TEXT("Error: no graph %s"), *GraphName.ToString());
	}
	if (Graph->Nodes.Num() == 0)
	{
		return TEXT("Error: the graph is empty");
	}
	MaxSize = FMath::Clamp(MaxSize, 256, 8192);
	TSharedRef<SGraphEditor> Editor = SNew(SGraphEditor)
		.GraphToEdit(Graph)
		.IsEditable(false)
		.ShowGraphStateOverlay(false);
	FWidgetRenderer Renderer(/*bUseGammaCorrection=*/false, /*bInClearTarget=*/true);  // linear: the PNG writer encodes sRGB once

	// First frames on a large canvas so every node widget gets built and measured
	FVector2D Size(2048, 2048);
	UTextureRenderTarget2D* Target = FWidgetRenderer::CreateTargetFor(Size, TF_Bilinear, false);
	Editor->SetViewLocation(FVector2D::ZeroVector, 1.f);
	if (SGraphPanel* Panel = Editor->GetGraphPanel())
	{
		Panel->Update();  // builds the node widgets (the editor does this on its first tick)
	}
	for (int32 Frame = 0; Frame < 3; ++Frame)
	{
		Renderer.DrawWidget(Target, Editor, Size, 0.1f);
	}

	// Frame all nodes: bounds in graph space, then one view at a zoom that fits MaxSize
	FSlateRect Bounds;
	bool bAny = false;
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		FSlateRect Rect;
		if (Node && Editor->GetBoundsForNode(Node, Rect, 0.f))
		{
			Bounds = bAny ? Bounds.Expand(Rect) : Rect;
			bAny = true;
		}
	}
	if (!bAny)
	{
		return TEXT("Error: no node could be measured");
	}
	const float Margin = 48.f;
	const FVector2D Extent(Bounds.Right - Bounds.Left + 2 * Margin, Bounds.Bottom - Bounds.Top + 2 * Margin);
	const float Zoom = FMath::Min(1.f, MaxSize / FMath::Max(Extent.X, Extent.Y));
	Size = FVector2D(FMath::CeilToInt(Extent.X * Zoom), FMath::CeilToInt(Extent.Y * Zoom));
	Target = FWidgetRenderer::CreateTargetFor(Size, TF_Bilinear, false);
	Editor->SetViewLocation(FVector2D(Bounds.Left - Margin, Bounds.Top - Margin), Zoom);
	for (int32 Frame = 0; Frame < 6; ++Frame)
	{
		Renderer.DrawWidget(Target, Editor, Size, 0.1f);
	}
	return KismoSaveTarget(Target, PngPath);
}
